"""Bounded, session-only matching of confirmed arrivals to Steam snapshots."""
from dataclasses import dataclass


@dataclass
class _Arrival:
    name: str
    candidates: frozenset
    expires: float
    confirmed_expires: float
    confirmed: bool = False
    single: str | None = None
    awaiting: bool = False


def _matching(options, forbidden=None):
    """Find one complete assignment; never choose one as identity evidence."""
    owners = {}

    def assign(key, seen):
        for ident in sorted(options[key]):
            if ident in seen or (key, ident) == forbidden:
                continue
            seen.add(ident)
            if ident not in owners or assign(owners[ident], seen):
                owners[ident] = key
                return True
        return False

    if not all(assign(key, set()) for key in options):
        return None
    return {key: ident for ident, key in owners.items()}


class DefenseArrivals:
    """Keep first-reading candidates until confirmation, without guessing order.

    Only associations shared by every possible one-to-one assignment are
    returned. An unconfirmed reading can block a conflict, never prove a role.
    """

    def __init__(self, pending_seconds=10, candidate_seconds=60):
        self.pending_seconds = pending_seconds
        self.candidate_seconds = candidate_seconds
        self.clear()

    def clear(self):
        self.peers = {}
        self.complete = True
        self.fresh = {}
        self.arrivals = {}
        self.blocked_until = 0

    def expire(self, now):
        self.arrivals = {key: value for key, value in self.arrivals.items() if now <= value.expires}
        self.fresh = {ident: until for ident, until in self.fresh.items() if now <= until}

    def update(self, peers, complete, now):
        self.expire(now)
        lost = set(self.peers) - set(peers)
        renamed = any(old and peers.get(ident) != old for ident, old in self.peers.items() if ident in peers)
        reliable = self.complete and complete and not lost and not renamed
        arrived = set(peers) - set(self.peers)
        if not reliable:
            # Losing a candidate must never make another candidate unique.
            self.arrivals.clear()
            self.fresh.clear()
        elif len(arrived) == 1:
            ident = next(iter(arrived))
            self.fresh[ident] = now + self.candidate_seconds
        if reliable and arrived:
            for value in self.arrivals.values():
                if value.awaiting:
                    value.candidates = frozenset(arrived)
                    value.awaiting = False
        self.peers = dict(peers)
        self.complete = complete

    def stage(self, key, name, bindings, excluded, now, *, confirmed=False):
        self.expire(now)
        if not self.complete or now < self.blocked_until:
            return
        if key in bindings.values():
            self.arrivals.pop(key, None)
            return
        value = self.arrivals.get(key)
        if value is None:
            if len(self.arrivals) >= 16:
                self.arrivals.clear()
                self.blocked_until = now + self.candidate_seconds
                return
            candidates = frozenset(set(self.peers) - set(bindings) - excluded)
            lifetime = self.candidate_seconds if candidates else self.pending_seconds
            value = _Arrival(name, candidates, now + min(15, lifetime), now + lifetime,
                             single=next(iter(candidates)) if len(self.peers) == len(candidates) == 1 else None,
                             awaiting=not candidates)
            self.arrivals[key] = value
        if confirmed and not value.confirmed:
            value.expires = value.confirmed_expires
        value.confirmed |= confirmed

    def discard(self, name=None):
        if name is None:
            self.arrivals.clear()
            self.fresh.clear()
        else:
            self.arrivals = {key: value for key, value in self.arrivals.items() if key[1] != name}

    def discard_role(self, role):
        self.arrivals = {key: value for key, value in self.arrivals.items() if key[0] != role}

    def has_role(self, role):
        return any(key[0] == role for key in self.arrivals)

    def tracks(self, key, now):
        return key in self.arrivals or now < self.blocked_until

    def consume(self, key):
        self.arrivals.pop(key, None)

    def resolve(self, bindings, excluded, now):
        self.expire(now)
        if not self.complete:
            return []
        self.arrivals = {key: value for key, value in self.arrivals.items()
                         if key not in bindings.values() and not (value.candidates & excluded)}
        available = set(self.peers) - set(bindings) - excluded
        options = {key: value.candidates & available for key, value in self.arrivals.items()
                   if value.confirmed and not value.awaiting and value.candidates & available}
        result = []
        while options:
            # An inconsistent group must not block an independent arrival.
            first = next(iter(options))
            group, members = {first}, set(options[first])
            while True:
                related = {key for key, candidates in options.items() if candidates & members}
                if related == group:
                    break
                group = related
                members = set().union(*(options[key] for key in group))
            component = {key: options.pop(key) for key in sorted(group)}
            assignment = _matching(component)
            if assignment is None:
                continue
            for key, ident in assignment.items():
                value = self.arrivals[key]
                if ident not in self.fresh and value.single != ident:
                    continue
                if any(not other.confirmed and ident in other.candidates for other in self.arrivals.values()):
                    continue
                if _matching(component, forbidden=(key, ident)) is None:
                    result.append((ident, key, value.name))
        return result
