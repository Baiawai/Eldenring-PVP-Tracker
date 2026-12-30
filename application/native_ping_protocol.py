"""Bounded private protocol for the optional native ETW ping collector.

Endpoints and opaque tokens stay in memory and must not enter diagnostics.
"""
import struct
import uuid
from collections import Counter

MAGIC = b'EPG1'
VERSION = 1
TABLE, QUERY, STOP, START = 1, 2, 3, 4
PAUSE, RESUME = 5, 6
READY, SNAPSHOT, ERROR, RECOVERED, HELLO, CLEANED = 16, 17, 18, 19, 20, 21
DIAGNOSTIC = 22
DIAGNOSTIC_COUNTERS = struct.Struct('<6Q')
DIAGNOSTIC_NAMES = ('udp_send', 'udp_receive', 'matched_send', 'matched_receive',
                    'samples', 'unmatched_receive')


def diagnostic_counts(payload):
    """Decode only fixed anonymous counters from the native helper."""
    if not isinstance(payload, bytes) or len(payload) != DIAGNOSTIC_COUNTERS.size:
        raise ValueError('invalid native ping diagnostic')
    return dict(zip(DIAGNOSTIC_NAMES, DIAGNOSTIC_COUNTERS.unpack(payload)))
HEADER = struct.Struct('<4sHHIQ')
COUNT = struct.Struct('<HH')
ENTRY = struct.Struct('<16sIHH')
RESULT = struct.Struct('<16sHHII')
MAX_PEERS = 16
MAX_PAYLOAD = COUNT.size + MAX_PEERS * max(ENTRY.size, RESULT.size)
ABSENT_PING = 0xffff
ABSENT_STAT = 0xffffffff


def frame(kind, seq, payload=b''):
    if not isinstance(payload, bytes) or len(payload) > MAX_PAYLOAD:
        raise ValueError('invalid native ping frame')
    if type(seq) is not int or not 0 <= seq < (1 << 64):
        raise ValueError('invalid native ping sequence')
    return HEADER.pack(MAGIC, VERSION, kind, len(payload), seq) + payload


def read_frame(read_exact):
    """Consume one frame via an exact-size bounded reader, rejecting malformed input."""
    header = read_exact(HEADER.size)
    if len(header) != HEADER.size:
        raise EOFError('native ping stream closed')
    magic, version, kind, size, seq = HEADER.unpack(header)
    if magic != MAGIC or version != VERSION or size > MAX_PAYLOAD:
        raise ValueError('invalid native ping header')
    payload = read_exact(size)
    if len(payload) != size:
        raise EOFError('native ping stream closed')
    return kind, seq, payload


def valid_endpoint(peer):
    """Read an explicitly supplied endpoint; never interpret booleans as integers."""
    if not isinstance(peer, dict):
        return None
    ipv4, port = peer.get('ipv4'), peer.get('port')
    if type(ipv4) is not int or type(port) is not int:
        return None
    if not 0 < ipv4 <= 0xffffffff or not 0 < port <= 65535:
        return None
    return ipv4, port


class PeerTable:
    """Map current Steam presences to fresh tokens and reject ambiguous endpoints."""
    def __init__(self):
        self.seq = 0
        self._peers = {}
        self._retired = set()
        # Aggregate counts only: the private endpoints and Steam identities
        # must never be copied into diagnostics or logs.
        self.diagnostic = {'visible': 0, 'with_endpoint': 0,
                           'accepted': 0, 'ambiguous': 0}

    def retire(self, identities):
        # A disconnect/reconnect may occur between command-thread wakeups.
        # Force fresh tokens even when the endpoint has not changed.
        self._retired.update(identities)

    def update(self, peers, visible_ids):
        visible_ids = set(visible_ids)
        candidates = []
        for peer in peers[:MAX_PEERS] if isinstance(peers, list) else ():
            if not isinstance(peer, dict):
                continue
            ident, endpoint = peer.get('id'), valid_endpoint(peer)
            if isinstance(ident, str) and ident in visible_ids and endpoint:
                candidates.append((ident, endpoint))
        ids = Counter(ident for ident, endpoint in candidates)
        endpoints = Counter(endpoint for ident, endpoint in candidates)
        wanted = {ident: endpoint for ident, endpoint in candidates
                  if ids[ident] == 1 and endpoints[endpoint] == 1}
        self.diagnostic = {'visible': len(visible_ids),
                           'with_endpoint': len(ids),
                           'accepted': len(wanted),
                           'ambiguous': len(ids.keys() - wanted.keys())}
        if (self.seq and not (self._retired & wanted.keys()) and
                {ident: value[1] for ident, value in self._peers.items()} == wanted):
            self._retired.clear()
            return None
        updated = {}
        for ident, endpoint in wanted.items():
            previous = self._peers.get(ident)
            token = (previous[0] if previous and previous[1] == endpoint and ident not in self._retired
                     else uuid.uuid4().bytes)
            updated[ident] = (token, endpoint)
        self._peers = updated
        self._retired.clear()
        self.seq += 1
        payload = COUNT.pack(len(updated), 0)
        for token, (ipv4, port) in updated.values():
            payload += ENTRY.pack(token, ipv4, port, 0)
        return frame(TABLE, self.seq, payload)

    def query(self):
        if not self.seq:
            raise ValueError('native ping table is not initialized')
        return frame(QUERY, self.seq)

    def stop(self):
        return frame(STOP, self.seq)

    def snapshot(self, seq, payload):
        """Return current metrics by Steam ID, or None for a stale snapshot."""
        if seq != self.seq:
            return None
        if len(payload) < COUNT.size:
            raise ValueError('invalid native ping snapshot')
        count, reserved = COUNT.unpack_from(payload)
        if reserved or count != len(self._peers) or len(payload) != COUNT.size + count * RESULT.size:
            raise ValueError('invalid native ping snapshot')
        tokens = {token: ident for ident, (token, _) in self._peers.items()}
        result = {}
        for index in range(count):
            token, ping, sample, average, jitter = RESULT.unpack_from(payload, COUNT.size + index * RESULT.size)
            ident = tokens.pop(token, None)
            if (ident is None or (ping != ABSENT_PING and ping >= 60000)
                    or (sample and (sample <= 0x8000 or ping == ABSENT_PING))):
                raise ValueError('invalid native ping snapshot')
            result[ident] = {'ping': None if ping == ABSENT_PING else ping,
                             'average_ping': None if average > 600000 else average / 10,
                             'jitter': None if jitter > 600000 else jitter / 10}
            if sample:
                result[ident]['ping_sample'] = sample & 0x7fff
        return result
