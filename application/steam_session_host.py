"""Session-scoped, conservative evidence about a Steam lobby owner.

The lobby owner is not independently proven to be the game-world host.  This
object never reads a database, retains a local Steam ID, or performs I/O.
"""
import math
import time

_LIFETIME = 120
_MAX_FIGHT = 86400
_BASE = '76561197960265729'
_MAX = '76561202255233023'


def _id(value):
    return (isinstance(value, str) and len(value) == 17 and value.isascii()
            and value.isdigit() and _BASE <= value <= _MAX)


def _time(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and 0 < value < 1000000000000 and math.isfinite(value))


def _participant_refs(participants):
    if not isinstance(participants, dict) or not all(
            _id(ident) and isinstance(value, dict) and type(value.get('id')) is int
            and value['id'] > 0 for ident, value in participants.items()):
        return None
    return tuple(sorted((ident, value['id']) for ident, value in participants.items()))


class SessionHost:
    """Latch one owner for a fight; contradictions permanently invalidate it."""

    def __init__(self, mode, excluded_revision=None):
        self.mode = mode
        self.excluded_revision = excluded_revision
        self.invalid = False
        self.kind = None
        self.peer_id = None
        self.peer_event_id = None
        self.seen_at = None
        self.revision = None
        self.last_revision = None
        self.departed = False
        self.departed_at = None
        self.departed_participants = None
        self.expired = False
        self.expired_at = None
        self.arena_participant_refs = None
        self.arena_quiet_end = False

    def invalidate(self):
        self.invalid = True
        self.kind = self.peer_id = self.peer_event_id = self.seen_at = self.revision = None
        self.departed = False
        self.departed_at = None
        self.departed_participants = None
        self.expired = False
        self.expired_at = None
        self.arena_participant_refs = None
        self.arena_quiet_end = False

    def observe(self, status, peers, participants, owner, *, host_since=None, now=None):
        if self.invalid or self.mode not in ('Arena', 'Invasion'):
            return
        if status != 'active':
            self.invalidate()
            return
        now = time.time() if now is None else now
        revision = owner.get('revision') if isinstance(owner, dict) else None
        if type(revision) is int and 0 < revision <= 9007199254740991:
            self.last_revision = revision
        else:
            revision = None
        # A typed EndAuthSession for the exact previously observed owner can
        # arrive before OCR sees the result.  Keep only that fight's proof;
        # an unknown disappearance, reconnect, new peer or later owner makes it
        # ambiguous.  The helper generation identifies the owner without
        # exposing an additional Steam ID.
        departed_revision = owner.get('departed_revision') if isinstance(owner, dict) else None
        departed_at = owner.get('departed_at') if isinstance(owner, dict) else None
        expired_revision = owner.get('expired_revision') if isinstance(owner, dict) else None
        expired_at = owner.get('expired_at') if isinstance(owner, dict) else None
        # A normal arena teardown can combine EndAuthSession and LeaveLobby
        # between two polls, clearing the helper's typed departure marker. If
        # the already-proved duel's sole peer is now absent, keep its existing
        # historical owner until the result. A reconnect, new owner, missing
        # snapshot, participant change or helper gap still invalidates it.
        refs = _participant_refs(participants)
        if (self.mode == 'Arena' and self.kind in ('peer', 'reporter')
                and (not self.departed or self.arena_quiet_end)
                and isinstance(owner, dict) and owner.get('observed') is False
                and departed_revision is None and expired_revision is None
                and revision is None and peers == [] and refs is not None
                and len(refs) == 1 and refs == self.arena_participant_refs
                and (self.kind != 'peer' or refs[0] == (self.peer_id, self.peer_event_id))
                and _time(now) and _time(host_since) and host_since <= now + 5
                and _time(self.seen_at) and -5 <= now - self.seen_at <= _MAX_FIGHT
                and (not self.arena_quiet_end or now >= self.departed_at)):
            if not self.arena_quiet_end:
                self.departed_at = now
            self.arena_quiet_end = True
            self.departed = True
            self.expired = False
            self.expired_at = None
            self.departed_participants = refs
            return
        if departed_revision is not None or expired_revision is not None or self.departed or (self.expired and revision is None):
            if self.kind is None and not self.departed and not self.expired:
                # The helper can still expose the previous fight's departure;
                # it is not evidence for this fight and must not prevent a
                # later fresh owner observation.
                return
            state = participants.get(self.peer_id) if isinstance(participants, dict) else None
            ids = [p.get('id') for p in peers if isinstance(p, dict)] if isinstance(peers, list) else []
            participant_refs = _participant_refs(participants)
            common = (self.kind in ('peer', 'reporter') and isinstance(owner, dict) and owner.get('observed') is False
                     and _time(now) and _time(host_since) and self.seen_at is not None
                     and isinstance(peers, list) and len(ids) == len(peers)
                     and all(_id(ident) for ident in ids) and len(ids) == len(set(ids))
                     and not any(p.get('lobby_owner') is True for p in peers)
                     and participant_refs is not None
                     and (self.mode != 'Arena' or participant_refs == self.arena_participant_refs)
                     and set(ids) <= set(participants)
                     and (not (self.departed or self.expired) or participant_refs == self.departed_participants))
            departure = (common and self.kind == 'peer' and expired_revision is None
                         and type(departed_revision) is int and departed_revision == self.revision
                         and _time(departed_at) and departed_at >= self.seen_at
                         and (not self.expired or departed_at >= self.expired_at)
                         and (not self.departed or departed_at == self.departed_at)
                         and departed_at <= now + 5 and now - departed_at <= _MAX_FIGHT
                         and self.peer_id not in ids and isinstance(state, dict)
                         and state.get('id') == self.peer_event_id)
            expiry = (common and not self.departed and departed_revision is None
                      and type(expired_revision) is int and expired_revision == self.revision
                      and _time(expired_at) and expired_at >= self.seen_at + _LIFETIME
                      and (not self.expired or expired_at == self.expired_at)
                      and expired_at <= now + 5 and now - expired_at <= _MAX_FIGHT
                      and ((self.kind == 'peer' and self.peer_id in ids and isinstance(state, dict)
                            and state.get('id') == self.peer_event_id)
                           or (self.kind == 'reporter' and self.mode == 'Arena'
                               and len(ids) == len(participant_refs) == 1)))
            valid = departure or expiry
            if not valid:
                self.invalidate()
                return
            self.departed = departure
            self.expired = expiry
            if departure:
                self.departed_at = departed_at
            if expiry:
                self.expired_at = expired_at
            self.departed_participants = participant_refs
            return
        if self.expired:
            # A later owner response cannot prove that the lobby, owner, or
            # authentication stayed unchanged between emitted snapshots.
            self.invalidate()
            return
        # A duel or invasion can outlast the helper's two-minute freshness
        # window. Its retained snapshot remains useful only for the owner and
        # generation already established in this same fight. The candidate,
        # participant, and revision checks below still reject contradictions.
        continuing_fight = (self.kind in ('peer', 'reporter')
                            and revision is not None and revision == self.revision
                            and not self.departed and not self.expired)
        if (not isinstance(owner, dict) or owner.get('observed') is not True or revision is None or
                type(owner.get('is_local')) is not bool or not _time(owner.get('seen_at')) or
                not _time(now) or not _time(host_since) or owner['seen_at'] > now + 5 or
                (now - owner['seen_at'] > _LIFETIME and
                 (not continuing_fight or (self.mode == 'Arena' and now - owner['seen_at'] > _MAX_FIGHT))) or
                host_since > now + 5 or
                (self.mode == 'Invasion' and owner['seen_at'] < host_since)):
            # A missing value before the first usable observation is normal.
            # Losing it later makes ownership for the whole fight uncertain.
            if self.kind is not None:
                self.invalidate()
            return
        if revision == self.excluded_revision and owner['seen_at'] < host_since:
            if self.kind is not None:
                self.invalidate()
            return
        if self.kind is not None and (revision != self.revision or owner['seen_at'] < self.seen_at):
            self.invalidate()
            return
        if not isinstance(peers, list) or not isinstance(participants, dict):
            self.invalidate()
            return
        ids = [peer.get('id') for peer in peers if isinstance(peer, dict)]
        if len(ids) != len(peers) or any(not _id(ident) for ident in ids) or len(set(ids)) != len(ids):
            self.invalidate()
            return
        owners = [peer for peer in peers if peer.get('lobby_owner') is True]
        if len(owners) > 1 or (owner['is_local'] and owners):
            self.invalidate()
            return
        # An arena fight only has an identifiable opponent when one peer was
        # independently observed for this session.
        if self.mode == 'Arena' and (len(peers) != 1 or len(participants) != 1):
            if self.kind is not None or len(peers) > 1 or len(participants) > 1:
                self.invalidate()
            return
        if self.mode == 'Arena':
            participant_refs = _participant_refs(participants)
            if (participant_refs is None or
                    (self.arena_participant_refs is not None and
                     self.arena_participant_refs != participant_refs)):
                self.invalidate()
                return
        if owner['is_local']:
            if self.mode != 'Arena':
                self.invalidate()
                return
            candidate = ('reporter', None, None)
        else:
            if not owners:
                if self.kind is not None:
                    self.invalidate()
                return
            ident = owners[0]['id']
            state = participants.get(ident)
            event_id = state.get('id') if isinstance(state, dict) else None
            if not isinstance(event_id, int) or isinstance(event_id, bool) or event_id <= 0:
                self.invalidate()
                return
            candidate = ('peer', ident, event_id)
        previous = (self.kind, self.peer_id, self.peer_event_id)
        if self.kind is not None and previous != candidate:
            self.invalidate()
            return
        self.kind, self.peer_id, self.peer_event_id = candidate
        self.seen_at = owner['seen_at']
        self.revision = revision
        if self.mode == 'Arena':
            self.arena_participant_refs = participant_refs
