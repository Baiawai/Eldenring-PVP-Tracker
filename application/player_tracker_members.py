"""Asynchronous, bounded lookup of publicly ranked Steam accounts.

Only positive matches are exposed. An absent account can mean a private
Steam profile, an unavailable service, or simply a lookup still in progress.
Nothing is written to the player's personal categories or history.
"""
from collections import OrderedDict
import logging
import threading
import time
from urllib.error import HTTPError

from application import network_retry, peer_rankings
from application.player_tracker_member_cache import MemberCache, TTL

_BATCH = 16
_MAX_CACHE = 65536
_MAX_PENDING = 65536
_MAX_TRACKED = 65536
_MIN_TTL = TTL
_INTERVAL = 10.0
_ERROR_BACKOFF = 60.0
_UNAVAILABLE_BACKOFF = 600.0
_BACKGROUND_INTERVAL = 5 * 60.0
_LOG = logging.getLogger(__name__)


def _permitted():
    return peer_rankings._tracker_member_permitted()


def _origin():
    return peer_rankings._origin()


def _identity():
    from application import online_leaderboard
    from application.leaderboard_namespaces import active_namespace
    return (active_namespace().prefix, online_leaderboard._settings()[1])


def _selected_character():
    from application import character_data_scope
    return character_data_scope.current_character()


def _request(ids, origin):
    return peer_rankings._request('All', ids, origin)


def _parse(payload, ids):
    if (not isinstance(payload, dict) or payload.get('mode') != 'All' or
            not isinstance(payload.get('entries'), list) or len(payload['entries']) > len(ids)):
        raise ValueError('invalid leaderboard peer response')
    matches = set()
    for entry in payload['entries']:
        ident = entry.get('steam_id') if isinstance(entry, dict) else None
        if ident not in ids or ident in matches:
            raise ValueError('invalid leaderboard peer identity')
        matches.add(ident)
    return matches


class TrackerMemberLookup:
    def __init__(self, request=_request, permission=_permitted, origin=_origin,
                 clock=time.monotonic, wait=None, selected_character=_selected_character,
                 store=None, identity=lambda: None):
        self._request = request
        self._permission = permission
        self._origin = origin
        self._clock = clock
        self._selected_character = selected_character
        self._store, self._identity = store, identity
        self._stored = {}
        self._wake = threading.Event()
        self._wait = wait or self._wake.wait
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._pending = OrderedDict()
        self._current_origin = None
        self._current_scope = None
        self._generation = 0
        self._revision = 0
        self._running = False
        self._next_request = 0.0
        self._retry_after = 0.0
        self._has_response = False
        self._last_error = False

    @staticmethod
    def _ids(steam_ids):
        if not isinstance(steam_ids, (list, tuple, set)):
            return (), True
        selected, seen = [], set()
        for value in steam_ids:
            if peer_rankings._steam_id(value) and value not in seen:
                if len(selected) >= _MAX_TRACKED:
                    return tuple(selected), True
                selected.append(value)
                seen.add(value)
        return tuple(selected), False

    def _context(self, enabled, scope):
        if not enabled or not isinstance(scope, str) or not scope:
            return None
        try:
            if self._selected_character() != scope or not self._permission():
                return None
            origin = self._origin()
            return (origin, self._identity()) if origin else None
        except Exception:
            return None

    def _clear_locked(self, *, forget=False):
        if self._cache or self._pending or self._current_origin is not None or self._current_scope is not None:
            if forget and self._store and self._current_origin is not None:
                self._store.forget(self._current_origin, self._current_scope)
            self._cache.clear()
            self._stored.clear()
            self._pending.clear()
            self._current_origin = None
            self._current_scope = None
            self._generation += 1
            self._revision += 1
            self._next_request = 0.0
            self._retry_after = 0.0
            self._has_response = False
            self._last_error = False
            self._wake.set()

    def _prepare(self, steam_ids, enabled, scope):
        ids, limited = self._ids(steam_ids)
        origin = self._context(enabled, scope)
        with self._lock:
            if not origin:
                self._clear_locked(forget=True)
                return ids, None, limited
            if self._current_origin != origin or self._current_scope != scope:
                self._clear_locked()
                self._current_origin = origin
                self._current_scope = scope
                if self._store:
                    now = self._clock()
                    self._stored = {key: (now + remaining, member) for key, (remaining, member)
                                    in self._store.load(origin, scope).items()}
            now = self._clock()
            restored = False
            for ident in ids:
                if ident not in self._cache and self._stored:
                    saved = self._stored.pop(MemberCache.key(ident), None)
                    if saved and saved[0] > now:
                        self._cache[ident] = saved
                        restored = True
            if restored:
                self._has_response = True
                self._revision += 1
            expired = [ident for ident in ids if ident in self._cache and self._cache[ident][0] <= now]
            if expired:
                for ident in expired:
                    self._cache.pop(ident, None)
                self._revision += 1
        return ids, origin, limited

    def snapshot(self, steam_ids, *, enabled=True, schedule=True, scope=None):
        """Read positives now; optionally queue unknown IDs for background lookup."""
        ids, origin, _ = self._prepare(steam_ids, enabled, scope)
        if not origin:
            return {}
        with self._lock:
            if origin != self._current_origin or scope != self._current_scope:
                return {}
            if schedule and self._clock() >= self._retry_after:
                for ident in ids:
                    if ident not in self._cache and ident not in self._pending and len(self._pending) < _MAX_PENDING:
                        self._pending[ident] = None
                if self._pending and not self._running:
                    self._running = True
                    try:
                        threading.Thread(target=self._run, name='player-tracker-members', daemon=True).start()
                    except Exception:
                        self._running = False
                self._wake.set()
            return {ident: True for ident in ids if ident in self._cache and self._cache[ident][1] is True}

    def pending(self, steam_ids, *, enabled=True, scope=None, renew=False):
        """Check queued IDs; renew is retained for older page clients."""
        ids, origin, _ = self._prepare(steam_ids, enabled, scope)
        if not origin:
            return False
        with self._lock:
            active = origin == self._current_origin and scope == self._current_scope and any(ident in self._pending for ident in ids)
            return active

    def available(self, steam_ids, *, enabled=True, scope=None):
        """Whether the permitted service has replied successfully, without network I/O."""
        if not isinstance(steam_ids, (list, tuple, set)):
            return False
        ids, origin, _ = self._prepare(steam_ids, enabled, scope)
        if not origin:
            return False
        with self._lock:
            return bool(origin == self._current_origin and scope == self._current_scope and not self._last_error and (self._has_response or not ids))

    def complete(self, steam_ids, *, enabled=True, scope=None):
        """A count is final only after every requested valid ID was checked."""
        ids, origin, limited = self._prepare(steam_ids, enabled, scope)
        if not origin or limited:
            return False
        with self._lock:
            return bool(origin == self._current_origin and scope == self._current_scope and not self._last_error and
                        all(ident in self._cache for ident in ids))

    def revision(self):
        with self._lock:
            return self._revision

    def _run(self):
        while True:
            with self._lock:
                if not self._pending:
                    self._running = False
                    return
                generation, origin, scope = self._generation, self._current_origin, self._current_scope
                delay = max(0.0, self._next_request - self._clock())
                batch = tuple(list(self._pending)[:_BATCH])
                if not delay:
                    self._next_request = self._clock() + _INTERVAL
            if self._context(True, scope) != origin:
                with self._lock:
                    if generation == self._generation:
                        self._clear_locked()
                continue
            if delay:
                self._wait(min(delay, 1.0))
                self._wake.clear()
                continue
            try:
                matches = _parse(self._request(batch, origin[0]), batch)
                if self._context(True, scope) != origin:
                    with self._lock:
                        if generation == self._generation:
                            self._clear_locked()
                    continue
                with self._lock:
                    if generation != self._generation:
                        continue
                    expiry = self._clock() + _MIN_TTL
                    for ident in batch:
                        self._pending.pop(ident, None)
                        self._cache[ident] = (expiry, ident in matches)
                        self._cache.move_to_end(ident)
                    while len(self._cache) > _MAX_CACHE:
                        self._cache.popitem(last=False)
                    self._has_response = True
                    self._last_error = False
                    self._revision += 1
                    if self._store:
                        self._store.save(origin, scope, {ident: ident in matches for ident in batch})
            except Exception as error:
                retry = _UNAVAILABLE_BACKOFF if isinstance(error, HTTPError) and error.code in (404, 405) else _ERROR_BACKOFF
                retry = max(retry, network_retry.retry_after(error) or 0)
                if isinstance(error, HTTPError):
                    error.close()
                with self._lock:
                    if generation == self._generation:
                        self._next_request = max(self._next_request, self._clock() + retry)
                        self._retry_after = self._next_request
                        # A failing or unsupported service must not launch an
                        # endless background scan. All unanswered IDs remain
                        # unknown; a later scheduled or page refresh can retry.
                        self._pending.clear()
                        self._last_error = True
                        self._revision += 1


_LOOKUP = TrackerMemberLookup(store=MemberCache(), identity=_identity)
_start_lock = threading.Lock()
_started = False


def _background_tick():
    """Prepare the selected character's known players, even with no page open."""
    scope = _selected_character()
    if not scope or not _permitted():
        _LOOKUP.snapshot([], enabled=False, scope=scope)
        return
    from application.detection_history import read_steam_history
    history = read_steam_history(character_id=scope)
    ids = [str(event['steam'].get('id', '')) for event in history if isinstance(event.get('steam'), dict)]
    _LOOKUP.snapshot(ids, scope=scope)


def _background_worker():
    wait = threading.Event()
    while True:
        try:
            _background_tick()
        except Exception:
            _LOG.warning('Unable to refresh optional player memberships')
        wait.wait(_BACKGROUND_INTERVAL)


def start():
    """Start one bounded, consent-gated scheduler for this tracker process."""
    global _started
    with _start_lock:
        if not _started:
            threading.Thread(target=_background_worker, name='player-membership-refresh', daemon=True).start()
            _started = True


def snapshot(steam_ids, *, enabled=True, schedule=True, scope=None):
    return _LOOKUP.snapshot(steam_ids, enabled=enabled, schedule=schedule, scope=scope)


def pending(steam_ids, *, enabled=True, scope=None, renew=False):
    return _LOOKUP.pending(steam_ids, enabled=enabled, scope=scope, renew=renew)


def available(steam_ids, *, enabled=True, scope=None):
    return _LOOKUP.available(steam_ids, enabled=enabled, scope=scope)


def complete(steam_ids, *, enabled=True, scope=None):
    return _LOOKUP.complete(steam_ids, enabled=enabled, scope=scope)


def revision():
    return _LOOKUP.revision()
