"""Exercise the actual helper serializer against Python's JSON consumer."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework compiler')
class SteamTrackerJsonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='tracker-json-test-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.harness = Path(cls.temporary.name) / 'tracker-json.exe'
        result = subprocess.run([
            str(CSC), '/nologo', '/target:exe', '/platform:x64', '/out:' + str(cls.harness),
            str(ROOT / 'application/steam_peers/TrackerJson.cs'),
            str(ROOT / 'tests/support/steam_tracker_json_harness.cs'),
        ], capture_output=True, text=True, errors='replace', timeout=30)
        if result.returncode:
            raise AssertionError('Cannot compile JSON test: ' + result.stdout + result.stderr)

    def run_case(self, mode):
        result = subprocess.run([str(self.harness), mode], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
        return result.stdout.decode('utf-8')

    def test_snapshot_matches_peer_protocol_in_french_culture(self):
        payload = json.loads(self.run_case('snapshot'))
        self.assertEqual(payload['status'], 'active')
        self.assertEqual(payload['lobby_owner_seen_at'], 173.25)
        self.assertEqual(payload['lobby_owner_revision'], 9223372036854775807)
        self.assertIsNone(payload['lobby_owner_departed_revision'])
        self.assertIs(payload['lobby_owner_is_local'], False)
        self.assertEqual(len(payload['peers']), 2)
        peer = payload['peers'][0]
        self.assertEqual(peer['name'], 'Éléanore "\\\n\t\x01 👾')
        self.assertEqual((peer['ping'], peer['average_ping'], peer['jitter'], peer['quality']), (42, 12.5, .25, .875))
        self.assertIs(peer['steam_friend'], True)
        self.assertIs(peer['lobby_owner'], True)
        self.assertIsNone(payload['peers'][1]['ping'])
        self.assertIsNone(payload['peers'][1]['steam_friend'])
        self.assertEqual(payload['peers'][1]['ip'], '127.0.0.1')

    def test_large_avatar_and_unsigned_diagnostic(self):
        self.assertEqual(len(json.loads(self.run_case('avatar'))['avatar_png']), 100000)
        self.assertEqual(json.loads(self.run_case('diagnostic'))['code'], 0xFFFFFFFF)

    def test_valid_surrogate_pairs_survive_and_unpaired_are_replaced(self):
        value = json.loads(self.run_case('surrogates'))['text']
        self.assertEqual(value, '\ufffdx\ufffd👾')

    def test_unsupported_numbers_objects_and_cycles_fail_explicitly(self):
        for mode in ('unsupported', 'dictionary', 'enum', 'nan', 'infinity', 'cycle'):
            with self.subTest(mode=mode):
                self.run_case(mode)


if __name__ == '__main__':
    unittest.main()
