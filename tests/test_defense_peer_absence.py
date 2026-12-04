import unittest

from application.defense_peer_absence import DefensePeerAbsence


class DefensePeerAbsenceTests(unittest.TestCase):
    def test_requires_fresh_continuous_distinct_observations(self):
        evidence = DefensePeerAbsence()
        evidence.observe(1, 'active', [], now=0)
        self.assertFalse(evidence.sustained(1, now=1))
        # A long gap cannot be filled merely by looking at an old snapshot.
        self.assertFalse(evidence.sustained(1, now=6))
        evidence.observe(1, 'active', [], now=6)
        for now in range(7, 11):
            evidence.observe(1, 'active', [], now=now)
        self.assertFalse(evidence.sustained(1, now=10))
        evidence.observe(1, 'active', [], now=11)
        self.assertTrue(evidence.sustained(1, now=11))
        self.assertFalse(evidence.sustained(1, now=14))
        self.assertFalse(evidence.sustained(2, now=11))

    def test_new_peers_errors_and_another_session_clear_evidence(self):
        for status, peers, session in [('active', [{'id': 'new'}], 1), ('disabled', [], 1),
                                       ('helper_error', [], 1), ('waiting_log', [], 1),
                                       ('active', None, 1), ('active', [], 2),
                                       ('active', [], None)]:
            evidence = DefensePeerAbsence()
            for now in range(6):
                evidence.observe(1, 'active', [], now=now)
            self.assertTrue(evidence.sustained(1, now=5))
            evidence.observe(session, status, peers, now=6)
            self.assertFalse(evidence.sustained(1, now=6), (status, peers, session))


if __name__ == '__main__':
    unittest.main()
