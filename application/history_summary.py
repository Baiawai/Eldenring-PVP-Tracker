"""Counts and a bounded time series for the complete filtered journal."""
from datetime import datetime


_EPOCH = datetime(1970, 1, 1)


class HistorySummary:
    """Accumulate the filtered journal, independently of the table cursor."""

    def __init__(self):
        self.total = 0
        self.types = dict(detection=0, steam=0, monitor=0)
        self.modes = dict(Arena=0, Invasion=0, Defense=0, System=0, Unknown=0)
        self.minutes = {}

    def add(self, ident, date, mode, category):
        self.total += 1
        if category in self.types:
            self.types[category] += 1
        if mode not in self.modes:
            mode = 'Unknown'
        self.modes[mode] += 1
        # Rows are ordered by descending ID. Only the newest link and the
        # counts per minute are needed, never the messages or player details.
        if self.minutes is None:
            return
        # Keep local clock readings on the journal's time axis, regardless
        # of the browser's time zone. Accept both space and T separators.
        try:
            elapsed = datetime.fromisoformat(date[:16]) - _EPOCH
        except (ValueError, TypeError):
            # Keep the counts but don't invent a date for a legacy event.
            self.minutes = None
            return
        key = elapsed.days * 1440 + elapsed.seconds // 60, mode
        if key in self.minutes:
            self.minutes[key][0] += 1
        else:
            self.minutes[key] = [1, ident]

    def _activity(self):
        if not self.minutes:
            return None
        first = min(self.minutes)[0]
        last = max(self.minutes)[0]
        minimum = (last - first) // 18 + 1
        steps = (1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080)
        step = next((size for size in steps if size >= minimum), ((minimum + 1439) // 1440) * 1440)
        start = first // step * step
        bins = [dict(total=0, counts={}, id=0) for _ in range((last - start) // step + 1)]
        for (minute, mode), (count, ident) in self.minutes.items():
            bucket = bins[(minute - start) // step]
            bucket['total'] += count
            bucket['counts'][mode] = bucket['counts'].get(mode, 0) + count
            bucket['id'] = max(bucket['id'], ident)
        return dict(first=first, last=last, start=start, step=step, bins=bins)

    def result(self):
        return dict(total=self.total, types=self.types, modes=self.modes, activity=self._activity())
