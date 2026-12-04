import unittest
from application.invasion_search import SearchVisibility


class SearchVisibilityTests(unittest.TestCase):
    def test_short_ocr_failure_does_not_rearm(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        self.assertFalse(gate.observe(True, False, 1))
        self.assertFalse(gate.observe(True, False, 3))
        self.assertFalse(gate.observe(True, True, 4))
        self.assertFalse(gate.observe(True, False, 8))
        self.assertFalse(gate.observe(True, True, 9))

    def test_sustained_absence_rearms_once(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        self.assertFalse(gate.observe(True, False, 1))
        self.assertFalse(gate.observe(True, False, 3))
        self.assertFalse(gate.observe(True, False, 6))
        self.assertTrue(gate.observe(True, True, 7))
        self.assertFalse(gate.observe(False, False, 8))

    def test_capture_pause_does_not_count_as_missing_frames(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, False, 0))
        self.assertFalse(gate.observe(True, False, 1))
        self.assertFalse(gate.observe(True, False, 60))
        self.assertFalse(gate.observe(True, False, 61))
        self.assertFalse(gate.observe(True, False, 65))
        self.assertTrue(gate.observe(True, True, 66))

    def test_focus_loss_discards_partial_absence_until_the_search_is_seen_again(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        self.assertFalse(gate.observe(True, False, 1))
        self.assertFalse(gate.observe(True, False, 3))
        # A focus change without any captured frame must still suspend the
        # previous absence, even when the gap is shorter than maximum_gap.
        gate.suspend()
        for now in (8, 10, 15, 30):
            self.assertFalse(gate.observe(True, False, now))
        self.assertFalse(gate.observe(True, True, 31))
        for now in (32, 34):
            self.assertFalse(gate.observe(True, False, now))
        self.assertFalse(gate.observe(True, False, 37))
        self.assertTrue(gate.observe(True, True, 38))

    def test_background_frames_cannot_prove_absence_even_if_the_message_is_seen(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        for now, visible in ((1, False), (4, True), (7, False), (20, False)):
            self.assertFalse(gate.observe(True, visible, now, absence_reliable=False))
        self.assertFalse(gate.observe(True, False, 26))
        self.assertFalse(gate.observe(True, True, 27))
        self.assertFalse(gate.observe(True, False, 28))
        self.assertFalse(gate.observe(True, False, 30))
        self.assertFalse(gate.observe(True, False, 33))
        self.assertTrue(gate.observe(True, True, 34))

    def test_ending_search_clears_suspension_for_a_later_search(self):
        gate = SearchVisibility()
        gate.suspend()
        self.assertFalse(gate.observe(False, False, 1))
        self.assertFalse(gate.observe(True, False, 2))
        self.assertFalse(gate.observe(True, False, 4))
        self.assertFalse(gate.observe(True, False, 7))
        self.assertTrue(gate.observe(True, True, 8))

    def test_focus_loss_invalidates_a_confirmed_absence_before_reappearance(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        for now in (1, 3, 7):
            self.assertFalse(gate.observe(True, False, now))
        gate.suspend()
        self.assertFalse(gate.observe(True, True, 10))

    def test_confirmed_absence_does_not_survive_an_unobserved_long_gap(self):
        gate = SearchVisibility()
        self.assertFalse(gate.observe(True, True, 0))
        for now in (1, 3, 7):
            self.assertFalse(gate.observe(True, False, now))
        self.assertFalse(gate.observe(True, True, 23))
