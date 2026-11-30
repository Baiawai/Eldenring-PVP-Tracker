import unittest

from application.score import calculate_score


class ScorePolicyTests(unittest.TestCase):
    def test_known_results_have_the_original_weights(self):
        self.assertEqual(calculate_score(20, 12, 2, 0, 0), 1.27)
        self.assertEqual(calculate_score(1, 0, 0, 1, 1), 0.08)
        self.assertEqual(calculate_score(0, 1, 0, 0, 0), -0.07)

    def test_no_result_and_unclassified_cannot_penalize_score(self):
        # The score function receives only the outcomes with an assigned
        # weight: missing and unclassified counters cannot affect it.
        self.assertEqual(calculate_score(3, 1, 0, 0, 0), 0.23)


if __name__ == '__main__':
    unittest.main()
