"""Short-lived estimates for a single live connection. No active probes."""
from bisect import bisect_right
from collections import deque
from statistics import median, pstdev


_STALE_SECONDS = 10
_MIN_SAMPLES = 5
_WINDOW = 10
_SPIKE_MS = 60


class NetworkWindow:
    def __init__(self):
        self._pings = deque(maxlen=_WINDOW)
        self._sample = None
        self._last_ping = self._last_update = None
        self._risk = self._improvement = None
        self._stability = self._spikes = self._delivery = None

    def _reset(self):
        self._pings.clear()
        self._risk = self._improvement = None
        self._stability = self._spikes = None

    def observe(self, now, ping, sample, jitter, local, remote):
        """One update per helper report, independent of how often cards refresh."""
        self._last_update = now
        quality = min((v for v in (local, remote) if v is not None), default=None)
        # Steam supplies single-precision fractions. Round before comparing
        # boundaries so a reported 97% doesn't become 96.999...%.
        self._delivery = None if quality is None else round(quality * 100, 1)
        if ping is None:
            self._reset()
            return
        # ETW may repeat its last reply indefinitely. The Steam fallback has
        # no counter and supplies one current estimate per helper poll.
        if sample is not None and sample == self._sample:
            return
        if ((sample is None) != (self._sample is None) or
                (sample is not None and self._sample is not None and sample < self._sample) or
                (self._last_ping is not None and now - self._last_ping >= _STALE_SECONDS)):
            self._reset()
        self._sample = sample
        self._last_ping = now
        self._pings.append(ping)
        if len(self._pings) < _MIN_SAMPLES:
            return

        center = median(self._pings)
        self._spikes = sum(value >= center + _SPIKE_MS for value in self._pings)
        spread = max(pstdev(self._pings), jitter or 0)
        self._stability = bisect_right((10, 25, 50), spread)
        delivery_risk = 0 if self._delivery is None else sum(
            self._delivery < threshold for threshold in (99, 97, 94))
        risk = max(bisect_right((80, 130, 180), center), self._stability,
                   min(3, self._spikes), delivery_risk)
        # Warn immediately, confirm recovery on two successive new readings.
        if self._risk is None or risk >= self._risk or risk == self._improvement:
            self._risk, self._improvement = risk, None
        else:
            self._improvement = risk

    def summary(self, now):
        current = self._last_ping is not None and now - self._last_ping < _STALE_SECONDS
        recent = self._last_update is not None and now - self._last_update < _STALE_SECONDS
        return {'risk': self._risk if current else None,
                'stability': self._stability if current else None,
                'spikes': self._spikes if current else None,
                'samples': len(self._pings) if current else 0,
                'delivery': self._delivery if recent else None}
