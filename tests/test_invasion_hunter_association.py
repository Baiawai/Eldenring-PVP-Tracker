import unittest

from application.overlay_peer_roles import RoleTracker


class InvasionHunterAssociationTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.host = {'id': '76561198000000001', 'name': 'Host Steam'}
        self.hunter = {'id': '76561198000000002', 'name': 'Hunter Steam'}
        self.other = {'id': '76561198000000003', 'name': 'Other Steam'}
        self.sighting = {'name': 'Hunter Game', 'role': 'hunter', 'event': 'joined',
                         'mode': 'Invasion', 'relation': 'opponent'}
        self.roles.begin_invasion()
        self.snapshot(self.host)

    def snapshot(self, *peers, owner=None):
        token = self.roles.update_peers('active', list(peers))
        self.roles.set_invasion_steam_host(self.host['id'] if owner is None else owner, token)

    def role(self, peer):
        return self.roles.annotate([peer])[0]['role']

    def test_hunter_after_steam_connection_with_distinct_names(self):
        self.now += 3
        self.snapshot(self.host, self.hunter)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.assertEqual(self.role(self.hunter), 'hunter')
        self.assertIsNone(self.role(self.host))

    def test_hunter_notification_before_steam_connection(self):
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.now += 3
        self.snapshot(self.host, self.hunter)
        self.assertEqual(self.role(self.hunter), 'hunter')

    def test_cooperator_can_be_inferred_before_or_after_connection(self):
        notice = {'name': 'Different Game Name', 'role': 'cooperator', 'event': 'joined',
                  'mode': 'Invasion', 'relation': 'opponent'}
        for notice_first in (True, False):
            with self.subTest(notice_first=notice_first):
                self.roles.begin_invasion()
                self.snapshot(self.host)
                if notice_first:
                    self.roles.stage_arrivals([notice])
                    self.roles.observe(notice)
                self.snapshot(self.host, self.hunter)
                if not notice_first:
                    self.roles.stage_arrivals([notice])
                    self.roles.observe(notice)
                self.assertEqual(self.role(self.hunter), 'cooperator')
                self.roles.observe({**notice, 'event': 'died'})
                self.assertEqual(self.role(self.hunter), 'cooperator')
                self.assertNotIn(self.hunter['id'], self.roles._bindings)

    def test_first_ocr_read_never_assigns_until_confirmed(self):
        self.roles.stage_arrivals([self.sighting, self.sighting])
        self.snapshot(self.host, self.hunter)
        self.assertIsNone(self.role(self.hunter))
        self.roles.stage_arrivals([self.sighting])
        self.assertIsNone(self.role(self.hunter))
        self.roles.observe(self.sighting)
        self.assertEqual(self.role(self.hunter), 'hunter')

    def test_old_unknown_peer_cannot_be_inferred(self):
        self.snapshot(self.host, self.other, owner='')
        self.snapshot(self.host, self.other)
        self.now += 3
        self.snapshot(self.host, self.other, self.hunter)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.assertIsNone(self.role(self.hunter))
        self.assertIsNone(self.role(self.other))

    def test_simultaneous_peers_or_competing_notifications_do_not_guess(self):
        other_sighting = {'name': 'Other Game', 'role': 'cooperator', 'event': 'joined',
                          'mode': 'Invasion', 'relation': 'opponent'}
        self.snapshot(self.host, self.hunter, self.other)
        self.roles.stage_arrivals([self.sighting, other_sighting])
        self.roles.observe(self.sighting)
        self.assertIsNone(self.role(self.hunter))
        self.assertIsNone(self.role(self.other))

        self.roles.begin_invasion()
        self.snapshot(self.host)
        self.snapshot(self.host, self.hunter)
        self.roles.stage_arrivals([self.sighting, other_sighting])
        self.roles.observe(self.sighting)
        self.assertIsNone(self.role(self.hunter))

    def test_owner_change_gap_and_expired_candidate_prevent_inference(self):
        for case in ('change', 'gap', 'expired'):
            with self.subTest(case=case):
                self.roles.begin_invasion()
                self.snapshot(self.host)
                self.snapshot(self.host, self.hunter)
                if case == 'change':
                    self.snapshot(self.host, self.hunter, owner=self.hunter['id'])
                elif case == 'gap':
                    self.roles.update_peers('helper_error', [])
                    self.snapshot(self.host, self.hunter)
                else:
                    self.now += 61
                    self.snapshot(self.host, self.hunter)
                self.roles.stage_arrivals([self.sighting])
                self.roles.observe(self.sighting)
                self.assertIsNone(self.role(self.hunter))

    def test_unverified_snapshot_cannot_infer_until_steam_owner_checked(self):
        self.roles.update_peers('active', [self.host, self.hunter])
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.assertIsNone(self.role(self.hunter))

    def test_outdated_host_verification_does_not_validate_a_new_snapshot(self):
        old = self.roles.update_peers('active', [self.host, self.hunter])
        current = self.roles.update_peers('active', [self.host, self.hunter])
        self.roles.set_invasion_steam_host(self.host['id'], old)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.assertIsNone(self.role(self.hunter))
        self.roles.set_invasion_steam_host(self.host['id'], current)
        self.assertIsNone(self.role(self.hunter))

    def test_lost_owner_proof_revokes_inferred_hunter(self):
        self.snapshot(self.host, self.hunter)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.assertEqual(self.role(self.hunter), 'hunter')
        self.snapshot(self.host, self.hunter, owner='')
        self.assertIsNone(self.role(self.hunter))

    def test_unrelated_departure_retains_display_but_not_role_evidence(self):
        self.snapshot(self.host, self.hunter)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        notice = {'name': 'Different Game Name', 'role': 'cooperator', 'event': 'joined',
                  'mode': 'Invasion', 'relation': 'opponent'}
        self.snapshot(self.host, self.hunter, self.other)
        self.roles.stage_arrivals([notice])
        self.roles.observe(notice)
        self.assertEqual(self.role(self.hunter), 'hunter')
        self.assertEqual(self.role(self.other), 'cooperator')
        self.snapshot(self.host, self.hunter)
        self.assertEqual(self.role(self.hunter), 'hunter')
        self.assertNotIn(self.hunter['id'], self.roles._bindings)
        self.snapshot(self.host, self.hunter, owner='')
        self.assertIsNone(self.role(self.hunter))

    def test_host_namesake_never_gets_hunter_role(self):
        sighting = {**self.sighting, 'name': self.host['name']}
        self.roles.stage_arrivals([sighting])
        self.roles.observe(sighting)
        self.snapshot(self.host)
        self.assertIsNone(self.role(self.host))

    def test_death_retires_confirmed_hunter(self):
        self.snapshot(self.host, self.hunter)
        self.roles.stage_arrivals([self.sighting])
        self.roles.observe(self.sighting)
        self.roles.observe({**self.sighting, 'event': 'died'})
        self.assertEqual(self.role(self.hunter), 'hunter')
        self.assertNotIn(self.hunter['id'], self.roles._bindings)


if __name__ == '__main__':
    unittest.main()
