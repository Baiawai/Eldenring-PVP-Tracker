"""Conservative correlation of a confirmed OCR death and later Steam exit.

This process-local helper never persists names or exports Steam identities.
It is not a proof of who dealt a final blow. The caller must additionally
validate session ownership, character and history provenance before storage.
"""
import math
import time
import unicodedata


def _key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold() if isinstance(value, str) else ''


def _valid_time(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and value >= 0)


def _peers(value):
    if not isinstance(value, dict) or len(value) > 16:
        return None
    result = {}
    for ident, info in value.items():
        if (not isinstance(ident, str) or len(ident) != 17 or not ident.isascii() or not ident.isdigit()
                or not isinstance(info, dict) or info.get('role') not in ('host', 'invader', 'ally', 'hunter', 'cooperator', None)):
            return None
        name = info.get('game_name')
        if name is not None and not isinstance(name, str):
            return None
        result[ident] = (info.get('role'), _key(name))
    return result


class DeathCorrelation:
    """Resolve one unidentified death only after an unambiguous exit window.

    Methods are deliberately not internally synchronized: a caller must use
    the same lock that protects peer and role snapshots for every invocation.
    """

    def __init__(self, *, window_seconds=20.0, clock=time.monotonic):
        if not _valid_time(window_seconds) or not 0 < window_seconds <= 60:
            raise ValueError('invalid_window')
        self.window = float(window_seconds)
        self.max_snapshot_gap = 5.0
        self.clock = clock
        self.reset()

    def reset(self):
        self.world = None
        self.current = None
        self.pending = None
        self.last_at = None
        self.blocked_until = 0.0

    def snapshot(self, world, status, peers, *, complete=False, now=None):
        """Observe a complete snapshot; return a resolved receipt or None."""
        now = self.clock() if now is None else now
        current = _peers(peers) if status == 'active' and complete is True else None
        if world is None or current is None or not _valid_time(now):
            self.reset()
            return None
        if self.world is not world or (self.last_at is not None and now < self.last_at):
            self.world, self.current, self.pending, self.last_at = world, current, None, now
            return None
        previous = self.current
        gap = self.last_at is not None and now - self.last_at > self.max_snapshot_gap
        pending = self.pending
        self.current, self.last_at = current, now
        if previous is None or pending is None:
            return None
        if gap:
            self.blocked_until = max(self.blocked_until, pending['deadline'])
            self.pending = None
            return None
        added, removed = set(current) - set(previous), set(previous) - set(current)
        # A concurrent arrival, reconnect, role change, second exit or a
        # first exit observed after the deadline makes the mapping ambiguous.
        changed = any(previous[ident] != current[ident] for ident in set(previous) & set(current))
        if added or changed or len(removed) > 1:
            self.blocked_until = max(self.blocked_until, pending['deadline'])
            self.pending = None
            return None
        if removed:
            ident = next(iter(removed))
            if pending['departed'] is not None or ident not in pending['candidates'] or now > pending['deadline']:
                self.blocked_until = max(self.blocked_until, pending['deadline'])
                self.pending = None
                return None
            pending['departed'] = ident
        if now < pending['deadline']:
            return None
        self.pending = None
        if pending['departed'] is None:
            return None
        return {'receipt': pending['receipt'], 'steam_id': pending['departed'],
                'role': pending['role'], 'death_peers': pending['death_peers']}

    def death(self, world, *, receipt, role, game_name, now=None):
        """Freeze a confirmed named, unlinked death, without claiming a peer."""
        now = self.clock() if now is None else now
        key = _key(game_name)
        if (world is None or world is not self.world or self.current is None
                or not _valid_time(now) or self.last_at is None or now < self.last_at
                or now - self.last_at > self.max_snapshot_gap
                or now < self.blocked_until
                or role not in ('invader', 'ally', 'hunter', 'cooperator')
                or not key or receipt is None):
            return False
        if self.pending is not None:
            if self.pending['receipt'] == receipt:
                return False
            # Two distinct death notifications within one correlation window
            # cannot safely be matched by disappearance order.
            self.blocked_until = max(self.blocked_until, self.pending['deadline'], now + self.window)
            self.pending = None
            return False
        candidates = frozenset(ident for ident, (bound_role, bound_name) in self.current.items()
                               if bound_role in (None, role) and (not bound_name or bound_name == key))
        if not candidates:
            return False
        self.pending = {'receipt': receipt, 'role': role, 'deadline': now + self.window,
                        'candidates': candidates, 'departed': None,
                        'death_peers': frozenset(self.current)}
        return True
