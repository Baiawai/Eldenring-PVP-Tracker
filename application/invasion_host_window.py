"""Bound Steam lobby-owner evidence to an identified invasion attempt."""
import threading


class InvasionHostWindow:
    """Keep the earliest recognized stage of the current invasion only."""

    def __init__(self):
        self._lock = threading.Lock()
        self._phase = None
        self._floor = None

    def reset(self):
        with self._lock:
            self._phase = self._floor = None

    def search(self, now):
        with self._lock:
            self._phase, self._floor = 'search', now

    def loading(self, now, prior_mode, prior_phase):
        with self._lock:
            if not (prior_mode == 'Invasion' and prior_phase == 'search'
                    and self._phase == 'search' and self._floor is not None
                    and self._floor <= now):
                self._floor = now
            self._phase = 'loading'

    def fight(self, now, prior_mode, prior_phase):
        with self._lock:
            if not (prior_mode == 'Invasion' and prior_phase in ('search', 'loading')
                    and self._phase == prior_phase and self._floor is not None
                    and self._floor <= now):
                self._floor = now
            self._phase = 'fight'

    def floor(self, fallback):
        with self._lock:
            if self._phase == 'fight' and self._floor is not None and self._floor <= fallback:
                return self._floor
            return fallback

    def pending_floor(self, phase, now):
        """Return only the boundary of the current recognized search/loading."""
        with self._lock:
            if (phase in ('search', 'loading') and self._phase == phase
                    and self._floor is not None and self._floor <= now):
                return self._floor
            return None
