"""Re-arm the invasion-search event after a sustained visible absence."""


class SearchVisibility:
    def __init__(self, absence_seconds=5.0, minimum_missing_frames=3, maximum_gap=15.0):
        self.absence_seconds = absence_seconds
        self.minimum_missing_frames = minimum_missing_frames
        self.maximum_gap = maximum_gap
        self.reset()

    def reset(self):
        self.missing_since = None
        self.missing_frames = 0
        self.last_observation = None
        self.awaiting_visible = False
        self.absence_confirmed = False

    def suspend(self):
        """Discard an absence across loss of focus until search is seen again."""
        self.reset()
        self.awaiting_visible = True

    def observe(self, searching, message_visible, now, *, absence_reliable=True):
        """Return true when a search reappears after a reliable sustained absence.

        Only calls made after an actual OCR frame count. Long gaps invalidate a
        pending absence, because the game may have been hidden or capture paused.
        """
        if not searching:
            self.reset()
            return False
        if not absence_reliable:
            self.suspend()
            return False
        if self.last_observation is not None and now - self.last_observation > self.maximum_gap:
            self.missing_since = None
            self.missing_frames = 0
            self.absence_confirmed = False
        if message_visible:
            reappeared = self.absence_confirmed and not self.awaiting_visible
            self.reset()
            self.last_observation = now
            return reappeared
        self.last_observation = now
        if self.absence_confirmed:
            return False
        if self.missing_since is None:
            self.missing_since = now
        self.missing_frames += 1
        if self.missing_frames >= self.minimum_missing_frames and now - self.missing_since >= self.absence_seconds:
            # Keep the existing search and history ID until the next search
            # notification. A focus loss can still invalidate this evidence.
            self.absence_confirmed = True
        return False
