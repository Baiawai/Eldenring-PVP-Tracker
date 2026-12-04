"""Conservative, delayed Steam departures for local PvP participant events.

A disappearing Steam peer establishes only a departure, not its cause.  A
nearby OCR death or world ending wins over an ambiguous departure so the same
event cannot be published twice.  This buffer never stores game names or writes
history itself; the history service validates and persists frozen snapshots.
"""
import threading
import time
import uuid


_CORRELATION_SECONDS = 20.0
# Steam emits snapshots approximately once per second; allow the complete
# 20-second death window to finish before publishing a neutral departure.
_DEPARTURE_DELAY_SECONDS = 21.0
_MAX_PEERS = 16


def _peer_ids(peers):
    if not isinstance(peers, list) or len(peers) > _MAX_PEERS:
        return None
    result = []
    for peer in peers:
        ident = peer.get('id') if isinstance(peer, dict) else None
        if (not isinstance(ident, str) or len(ident) != 17 or not ident.isascii()
                or not ident.isdigit() or not '76561197960265729' <= ident <= '76561202255233023'):
            return None
        result.append(ident)
    return frozenset(result) if len(result) == len(set(result)) else None


class DepartureBuffer:
    def __init__(self, *, clock=time.monotonic, wall_clock=time.time, new_id=uuid.uuid4):
        self._clock, self._wall_clock, self._new_id = clock, wall_clock, new_id
        self._lock = threading.Lock()
        self._token = None
        self._epoch = 0
        self._pending = {}
        self._deaths = {}
        self._recent_departures = []

    @staticmethod
    def _cancel(history, event_ids):
        cancel = getattr(history, 'cancel_pvp_terminal_event', None)
        if callable(cancel):
            for event_id in event_ids:
                cancel(event_id)

    def clear(self, history):
        with self._lock:
            events = list(self._pending)
            self._pending.clear()
            self._deaths.clear()
            self._recent_departures.clear()
            self._token = None
            self._epoch += 1
        self._cancel(history, events)

    def begin_death(self):
        """Block concurrent exits until the confirmed OCR death is inspected."""
        marker, now = object(), self._clock()
        with self._lock:
            self._deaths[marker] = {'at': now, 'subject': None, 'inflight': True}
        return marker

    def finish_death(self, history, marker, subject_id=None):
        now = self._clock()
        with self._lock:
            death = self._deaths.get(marker)
            if not death:
                return
            death['subject'], death['inflight'] = subject_id, False
            cancelled = [event_id for event_id, item in self._pending.items()
                         if abs(item['at'] - death['at']) <= _CORRELATION_SECONDS
                         and (subject_id is None or subject_id == item['subject'])]
            for event_id in cancelled:
                self._pending.pop(event_id, None)
            self._prune_locked(now)
        self._cancel(history, cancelled)

    def note_known_departure(self, history, subject_id):
        """Remember an OCR-confirmed departure already published for this ID."""
        if not isinstance(subject_id, str):
            return
        now = self._clock()
        with self._lock:
            self._recent_departures.append((now, subject_id))
            cancelled = [event_id for event_id, item in self._pending.items()
                         if item['subject'] == subject_id and abs(now - item['at']) <= _CORRELATION_SECONDS]
            for event_id in cancelled:
                self._pending.pop(event_id, None)
            self._prune_locked(now)
        self._cancel(history, cancelled)

    def finish_session(self, history):
        """Suppress nearby exits which may be the same terminal event."""
        now = self._clock()
        with self._lock:
            cancelled, commit = [], []
            for event_id, item in self._pending.items():
                if now - item['at'] <= _CORRELATION_SECONDS:
                    cancelled.append(event_id)
                else:
                    commit.append((event_id, item['reason']))
            self._pending.clear()
            self._deaths.clear()
            self._recent_departures.clear()
            self._epoch += 1
        self._cancel(history, cancelled)
        save = getattr(history, 'commit_pvp_terminal_event', None)
        if callable(save):
            for event_id, reason in commit:
                save(event_id, reason=reason) if reason else save(event_id)

    def _prune_locked(self, now):
        self._deaths = {marker: value for marker, value in self._deaths.items()
                        if value['inflight'] or now - value['at'] <= _CORRELATION_SECONDS}
        self._recent_departures = [(when, ident) for when, ident in self._recent_departures
                                   if now - when <= _CORRELATION_SECONDS]

    def _blocked_locked(self, subject, now):
        return (any(now - death['at'] <= _CORRELATION_SECONDS and
                    (death['inflight'] or death['subject'] is None or death['subject'] == subject)
                    for death in self._deaths.values()) or
                any(ident == subject and now - when <= _CORRELATION_SECONDS
                    for when, ident in self._recent_departures))

    def observe_before_update(self, history, roles, mode, status, peers, *, enabled, allow_stage=True):
        """Stage one proven Steam exit before either subsystem forgets it."""
        getter = getattr(history, 'pvp_departure_token', None)
        capture = getattr(roles, 'with_pvp_terminal_snapshot', None)
        stage = getattr(history, 'stage_pvp_terminal_event', None)
        commit = getattr(history, 'commit_pvp_terminal_event', None)
        current = _peer_ids(peers) if status == 'active' else None
        if not enabled or mode not in ('Invasion', 'Defense') or current is None or not all(
                callable(value) for value in (getter, capture, stage, commit)):
            self.clear(history)
            return
        token = getter(mode)
        if token is None:
            self.clear(history)
            return
        now = self._clock()
        with self._lock:
            cancelled = []
            if token is not self._token:
                cancelled = list(self._pending)
                self._pending.clear()
                # The first snapshot can race an OCR death in the same world.
                # Preserve that marker until an actual world change is known.
                if self._token is not None:
                    self._deaths.clear()
                    self._recent_departures.clear()
                self._token = token
                self._epoch += 1
            self._prune_locked(now)
            ready = [(event_id, item['reason']) for event_id, item in self._pending.items()
                     if now - item['at'] >= _DEPARTURE_DELAY_SECONDS
                     and not self._blocked_locked(item['subject'], now)]
            for event_id, _ in ready:
                self._pending.pop(event_id, None)
            epoch = self._epoch
        self._cancel(history, cancelled)
        for event_id, reason in ready:
            commit(event_id, reason=reason) if reason else commit(event_id)

        # A recently sealed world may still validate an already frozen exit;
        # it must never accept fresh participants or new exit observations.
        if not allow_stage:
            return

        def freeze(snapshot):
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get('peers'), frozenset):
                return None
            previous = snapshot['peers']
            removed, added = previous - current, current - previous
            if len(removed) != 1 or added:
                return None
            subject = next(iter(removed))
            role = (snapshot.get('roles') or {}).get(subject, {}).get('role', 'unknown')
            if role not in ('host', 'invader', 'ally', 'hunter', 'unknown'):
                return None
            with self._lock:
                if (epoch != self._epoch or token is not self._token or self._blocked_locked(subject, now)
                        or any(item['subject'] == subject for item in self._pending.values())):
                    return None
            event_id = str(self._new_id())
            if not stage(token, snapshot, event_type='departure', subject_role=role,
                         subject_is_reporter=False, subject_steam_id=subject, reason=None,
                         event_id=event_id, occurred_at=self._wall_clock()):
                return None
            return event_id, subject

        staged = capture(mode, freeze)
        if not staged:
            return
        event_id, subject = staged
        with self._lock:
            keep = epoch == self._epoch and token is self._token and not self._blocked_locked(subject, self._clock())
            if keep:
                self._pending[event_id] = {'subject': subject, 'at': now, 'reason': None}
        if not keep:
            self._cancel(history, [event_id])

    def stage_confirmed(self, history, roles, mode, sighting):
        """Retain an OCR-confirmed departure and its proven reason for the same window."""
        if mode not in ('Invasion', 'Defense') or not isinstance(sighting, dict):
            return False
        event = sighting.get('event')
        reason = {'left': 'left', 'dismissed': 'dismissed', 'completed': 'left'}.get(event)
        role = {'ally': 'ally', 'cooperator': 'ally', 'hunter': 'hunter', 'invader': 'invader'}.get(sighting.get('role'))
        if reason is None or role is None or sighting.get('mode') != mode:
            return False
        token = history.pvp_departure_token(mode)
        if token is None:
            return False
        now = self._clock()
        with self._lock:
            if self._token is None:
                self._token = token
            if self._token is not token:
                return False
            epoch = self._epoch

        def freeze(snapshot):
            subject = snapshot.get('subject_steam_id') if isinstance(snapshot, dict) else None
            if not isinstance(subject, str):
                return None
            with self._lock:
                if epoch != self._epoch or token is not self._token or self._blocked_locked(subject, now):
                    return None
                for item in self._pending.values():
                    if item['subject'] == subject:
                        item['reason'] = reason
                        return 'existing', subject
            event_id = str(self._new_id())
            if not history.stage_pvp_terminal_event(token, snapshot, event_type='departure',
                    subject_role=role, subject_is_reporter=False, subject_steam_id=subject,
                    reason=None, event_id=event_id, occurred_at=self._wall_clock()):
                return None
            return event_id, subject

        staged = roles.with_pvp_departure_snapshot(sighting, freeze)
        if not staged:
            return False
        event_id, subject = staged
        if event_id == 'existing':
            return True
        with self._lock:
            keep = (epoch == self._epoch and token is self._token and
                    not self._blocked_locked(subject, self._clock()) and
                    not any(item['subject'] == subject for item in self._pending.values()))
            if keep:
                self._pending[event_id] = {'subject': subject, 'at': now, 'reason': reason}
        if not keep:
            self._cancel(history, [event_id])
        return keep
