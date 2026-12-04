import sqlite3
import unittest
import uuid

from application import steam_observation_consent as consent, steam_observation_game_names as names
from application.leaderboard_namespaces import LeaderboardNamespace


class ObservationGameNamesTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.ns = LeaderboardNamespace.production()
        self.installation, self.owner = str(uuid.uuid4()), str(uuid.uuid4())
        self.db.execute('BEGIN IMMEDIATE')
        consent.set_publication_consent(self.db, self.ns, self.owner, True)
        self.epochs = consent.ensure_initial_epochs(self.db, self.ns, self.owner)
        self.db.commit()
        self.calls = []
        self.tombstones = set()
        self.lose_name_ack = False

    def server(self, command):
        kind = next(iter(command))
        payload = command[kind]
        self.calls.append((kind, dict(payload)))
        key = (kind, payload['global_epoch'], payload.get('character_id', ''), payload.get('character_epoch', ''))
        if payload['action'].startswith('revoke_'):
            self.tombstones.add(key)
        elif key in self.tombstones:
            raise ValueError('epoch_revoked')
        if kind == 'game_name_consent' and self.lose_name_ack:
            self.lose_name_ack = False
            raise TimeoutError('synthetic acknowledgement lost')
        capability = 'observation_consent_supported' if kind == 'observation_consent' else 'game_names_supported'
        return {capability: True, kind: payload}

    def transmit(self, command):
        return names.transmit(command, self.server)

    def test_paired_grants_use_exact_same_epochs(self):
        consent.prepare_grants(self.db, self.ns, self.installation, {self.owner}, self.transmit, lambda: True)
        self.assertEqual([kind for kind, _ in self.calls],
                         ['observation_consent', 'game_name_consent', 'observation_consent', 'game_name_consent'])
        self.assertEqual(self.calls[0][1], self.calls[1][1])
        self.assertEqual(self.calls[2][1], self.calls[3][1])
        self.assertEqual(consent.acknowledged(self.db, self.ns, self.installation, {self.owner}),
                         {self.owner: self.epochs})

    def test_name_grant_lost_ack_retains_attempt_and_withdraws_both_before_regrant(self):
        self.lose_name_ack = True
        with self.assertRaises(TimeoutError):
            consent.prepare_grants(self.db, self.ns, self.installation, {self.owner}, self.transmit, lambda: True)
        self.assertEqual(consent.acknowledged(self.db, self.ns, self.installation, {self.owner}), {})
        self.db.execute('BEGIN IMMEDIATE')
        consent.begin_global_withdrawal(self.db, self.ns)
        self.db.commit()
        self.assertTrue(consent.drain_revocations(self.db, self.ns, self.installation, self.transmit))
        self.assertEqual([kind for kind, _ in self.calls],
                         ['observation_consent', 'game_name_consent', 'observation_consent', 'game_name_consent'])
        for kind in ('observation_consent', 'game_name_consent'):
            with self.assertRaisesRegex(ValueError, 'epoch_revoked'):
                self.server({kind: {'action': 'grant_global', 'global_epoch': self.epochs[0]}})

    def test_missing_name_capability_never_acknowledges_observation_grant(self):
        def partial(command):
            if 'observation_consent' in command:
                return {'observation_consent_supported': True, 'observation_consent': command['observation_consent']}
            return {'game_names_supported': False}
        with self.assertRaisesRegex(ValueError, 'invalid_game_name_consent'):
            consent.prepare_grants(self.db, self.ns, self.installation, {self.owner},
                                   lambda command: names.transmit(command, partial), lambda: True)
        self.assertEqual(consent.acknowledged(self.db, self.ns, self.installation, {self.owner}), {})

    def test_withdrawal_stays_queued_until_both_acknowledgements_arrive(self):
        consent.prepare_grants(self.db, self.ns, self.installation, {self.owner}, self.transmit, lambda: True)
        self.db.execute('BEGIN IMMEDIATE')
        consent.set_publication_consent(self.db, self.ns, self.owner, False)
        self.db.commit()
        self.lose_name_ack = True
        with self.assertRaises(TimeoutError):
            consent.drain_revocations(self.db, self.ns, self.installation, self.transmit)
        self.assertTrue(consent.publication_decision(self.db, self.ns, self.owner)['delete_pending'])
        self.assertTrue(consent.drain_revocations(self.db, self.ns, self.installation, self.transmit))
        self.assertFalse(consent.publication_decision(self.db, self.ns, self.owner)['delete_pending'])

    def test_malformed_commands_never_reach_transport(self):
        invalid = [None, {}, {'observation_consent': {}},
                   {'observation_consent': {'action': 'grant_global', 'global_epoch': 'not-a-uuid'}},
                   {'observation_consent': {'action': 'grant_character', 'global_epoch': self.epochs[0]}},
                   {'observation_consent': {'action': 'grant_global', 'global_epoch': self.epochs[0],
                                            'unexpected': 'field'}}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'invalid_observation_consent'):
                names.transmit(value, self.server)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
