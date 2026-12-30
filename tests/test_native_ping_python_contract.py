import io
import unittest
import uuid

import win32con
import win32file
import win32pipe

from application import native_ping_protocol as protocol
from application import native_ping_transport as transport


class NativePingProtocolTests(unittest.TestCase):
    def test_native_diagnostic_has_only_expected_aggregate_counters(self):
        raw = protocol.DIAGNOSTIC_COUNTERS.pack(10, 9, 8, 7, 6, 2)
        self.assertEqual(protocol.diagnostic_counts(raw), {
            'udp_send': 10, 'udp_receive': 9, 'matched_send': 8,
            'matched_receive': 7, 'samples': 6, 'unmatched_receive': 2})
        with self.assertRaises(ValueError):
            protocol.diagnostic_counts(raw + b'x')

    def test_table_and_result_round_trip(self):
        table = protocol.PeerTable()
        raw = table.update([{'id': 'a', 'ipv4': 0x01020304, 'port': 1234}], {'a'})
        kind, seq, payload = protocol.read_frame(io.BytesIO(raw).read)
        self.assertEqual((kind, seq), (protocol.TABLE, 1))
        self.assertEqual(protocol.COUNT.unpack_from(payload), (1, 0))
        token, ip, port, reserved = protocol.ENTRY.unpack_from(payload, protocol.COUNT.size)
        self.assertEqual((ip, port, reserved), (0x01020304, 1234, 0))
        metrics = protocol.COUNT.pack(1, 0) + protocol.RESULT.pack(token, 31, 0, 315, 27)
        self.assertEqual(table.snapshot(seq, metrics), {'a': {'ping': 31, 'average_ping': 31.5, 'jitter': 2.7}})
        self.assertIsNone(table.update([{'id': 'a', 'ipv4': ip, 'port': port}], {'a'}))

    def test_reconnect_discards_token_and_stale_snapshots(self):
        table = protocol.PeerTable()
        endpoint = {'id': 'a', 'ipv4': 1, 'port': 2}
        first = table.update([endpoint], {'a'})
        old_token = protocol.ENTRY.unpack_from(first, protocol.HEADER.size + protocol.COUNT.size)[0]
        table.update([], set())
        second = table.update([endpoint], {'a'})
        token = protocol.ENTRY.unpack_from(second, protocol.HEADER.size + protocol.COUNT.size)[0]
        self.assertNotEqual(token, old_token)
        stale = protocol.COUNT.pack(1, 0) + protocol.RESULT.pack(old_token, 1, 0, 10, 0)
        self.assertIsNone(table.snapshot(1, stale))
        with self.assertRaises(ValueError):
            table.snapshot(table.seq, stale)

    def test_ambiguous_endpoint_or_identity_never_associated(self):
        table = protocol.PeerTable()
        peers = [{'id': 'a', 'ipv4': 1, 'port': 2}, {'id': 'b', 'ipv4': 1, 'port': 2}]
        raw = table.update(peers, {'a', 'b'})
        self.assertEqual(protocol.COUNT.unpack_from(raw, protocol.HEADER.size), (0, 0))
        self.assertEqual(table.diagnostic, {'visible': 2, 'with_endpoint': 2,
                                            'accepted': 0, 'ambiguous': 2})
        peers[1] = {'id': 'a', 'ipv4': 3, 'port': 4}
        self.assertIsNone(table.update(peers, {'a'}))
        self.assertEqual(table.diagnostic, {'visible': 1, 'with_endpoint': 1,
                                            'accepted': 0, 'ambiguous': 1})

    def test_diagnostic_counts_missing_and_unique_endpoints_without_identifiers(self):
        table = protocol.PeerTable()
        table.update([{'id': 'private-player', 'ipv4': 16909060, 'port': 54321},
                      {'id': 'missing', 'ipv4': None, 'port': 0}],
                     {'private-player', 'missing', 'not-in-envelope'})
        self.assertEqual(table.diagnostic, {'visible': 3, 'with_endpoint': 1,
                                            'accepted': 1, 'ambiguous': 0})
        self.assertNotIn('private-player', repr(table.diagnostic))
        self.assertNotIn('16909060', repr(table.diagnostic))
        self.assertNotIn('54321', repr(table.diagnostic))

    def test_disconnect_reconnect_between_table_sends_gets_a_new_token(self):
        table = protocol.PeerTable()
        peer = {'id': 'a', 'ipv4': 1, 'port': 2}
        old = table.update([peer], {'a'})
        old_token = protocol.ENTRY.unpack_from(old, protocol.HEADER.size + protocol.COUNT.size)[0]
        table.retire({'a'})
        new = table.update([peer], {'a'})
        new_token = protocol.ENTRY.unpack_from(new, protocol.HEADER.size + protocol.COUNT.size)[0]
        self.assertNotEqual(old_token, new_token)

    def test_invalid_endpoints_never_sent(self):
        table = protocol.PeerTable()
        peers = [{'id': 'a', 'ipv4': True, 'port': 42}, {'id': 'b', 'ipv4': 5, 'port': 0},
                 {'id': 'c', 'ipv4': 0x100000000, 'port': 1}]
        raw = table.update(peers, {'a', 'b', 'c'})
        self.assertEqual(protocol.COUNT.unpack_from(raw, protocol.HEADER.size), (0, 0))

    def test_truncated_oversized_and_invalid_results_are_rejected(self):
        with self.assertRaises(EOFError):
            protocol.read_frame(io.BytesIO(b'EPG1').read)
        oversized = protocol.HEADER.pack(protocol.MAGIC, 1, protocol.SNAPSHOT, protocol.MAX_PAYLOAD + 1, 1)
        with self.assertRaises(ValueError):
            protocol.read_frame(io.BytesIO(oversized).read)
        table = protocol.PeerTable()
        raw = table.update([{'id': 'a', 'ipv4': 1, 'port': 2}], {'a'})
        token = protocol.ENTRY.unpack_from(raw, protocol.HEADER.size + protocol.COUNT.size)[0]
        with self.assertRaises(ValueError):
            table.snapshot(1, protocol.COUNT.pack(1, 0) + protocol.RESULT.pack(token, 60000, 0, 0xffffffff, 0xffffffff))
        payload = protocol.COUNT.pack(1, 0) + protocol.RESULT.pack(token, 1, 0, 600001, 10)
        self.assertEqual(table.snapshot(1, payload)['a'], {'ping': 1, 'average_ping': None, 'jitter': 1})

    def test_optional_sample_counter_is_bound_to_a_real_ping(self):
        table = protocol.PeerTable()
        raw = table.update([{'id': 'a', 'ipv4': 1, 'port': 2}], {'a'})
        token = protocol.ENTRY.unpack_from(raw, protocol.HEADER.size + protocol.COUNT.size)[0]
        def result(ping, counter):
            payload = protocol.COUNT.pack(1, 0) + protocol.RESULT.pack(token, ping, counter, 0, 0)
            return table.snapshot(1, payload)['a']
        self.assertEqual(result(31, 0x8001)['ping_sample'], 1)
        self.assertEqual(result(31, 0xffff)['ping_sample'], 32767)
        self.assertNotIn('ping_sample', result(31, 0))
        for ping, counter in ((31, 1), (31, 0x8000), (protocol.ABSENT_PING, 0x8001)):
            with self.assertRaises(ValueError):
                result(ping, counter)

    def test_synthetic_local_pipe_writes_exact_binary_frame(self):
        path = r'\\.\pipe\EldenPingTest-' + uuid.uuid4().hex
        server = win32pipe.CreateNamedPipe(path, win32pipe.PIPE_ACCESS_DUPLEX | transport._FIRST_PIPE_INSTANCE,
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT |
            win32pipe.PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, transport._security_attributes())
        client = None
        try:
            client = win32file.CreateFile(path, win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                          0, None, win32con.OPEN_EXISTING, 0, None)
            expected = protocol.frame(protocol.QUERY, 1)
            transport.write_frame(server, expected)
            _, actual = win32file.ReadFile(client, len(expected))
            self.assertEqual(actual, expected)
        finally:
            if client:
                client.Close()
            server.Close()


if __name__ == '__main__':
    unittest.main()
