"""Short-lived Steam absence evidence, scoped to one defense combat."""
import threading
import time


class DefensePeerAbsence:
    def __init__(self, *, minimum=5.0, max_gap=2.5, max_age=2.5):
        self.minimum, self.max_gap, self.max_age = minimum, max_gap, max_age
        self._lock = threading.Lock()
        self._state = None

    def observe(self, session, status, peers, *, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            if session is None or status != 'active' or not isinstance(peers, list) or peers:
                self._state = None
                return
            old = self._state
            if old is None or old[0] != session or now < old[2] or now - old[2] > self.max_gap:
                self._state = (session, now, now)
            else:
                self._state = (session, old[1], now)

    def sustained(self, session, *, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            state = self._state
            return bool(session is not None and state is not None and state[0] == session
                        and 0 <= now - state[2] <= self.max_age and state[2] - state[1] >= self.minimum)
