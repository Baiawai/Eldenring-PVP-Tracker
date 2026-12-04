import importlib
import sys
import unittest
from unittest.mock import patch

from application import service_contract as contract
from store.check_publication import publication_errors
from tests.support.service_contract_fixture import contract_patch


class ServiceContractTests(unittest.TestCase):
    def test_public_checkout_can_import_without_private_contract_but_cannot_resolve(self):
        with patch.dict(sys.modules, {'application._private_service_contract': None}):
            importlib.reload(contract)
            with self.assertRaisesRegex(ValueError, 'service_contract_unavailable'):
                contract.resolve('remote:register')

    def test_resolves_scalar_parameter_and_query_without_changing_origin(self):
        ident = '00000000-0000-4000-8000-000000000001'
        with contract_patch():
            self.assertEqual(contract.resolve('remote:register'), '/fixture/register')
            self.assertEqual(contract.resolve('remote:character/' + ident), '/fixture/character/' + ident)
            self.assertEqual(contract.resolve('remote:character_enriched_consent/' + ident), '/fixture/character_enriched_consent/' + ident)
            self.assertEqual(contract.resolve('remote:ranking?mode=Arena&page=2'), '/fixture/ranking?mode=Arena&page=2')

    def test_rejects_unknown_operation_path_injection_and_malformed_contract(self):
        with contract_patch():
            for operation in ('https://example.invalid', '//example.invalid', 'remote:unknown',
                              'remote:character/../register', 'remote:profile/suffix',
                              'remote:character/fixture', 'remote:register?x=1', 'remote:ranking?x=\r\n'):
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'service_operation_invalid'):
                    contract.resolve(operation)
            version, routes = contract._load_contract()
        for invalid in ('https://example.invalid', '//example.invalid/path', '/path/../escape', '/path?x=1', '/path\\escape'):
            with self.subTest(path=invalid), self.assertRaisesRegex(ValueError, 'service_contract_invalid'):
                contract.validate_contract(version, dict(routes, **{'remote:register': invalid}))
        with self.assertRaisesRegex(ValueError, 'service_contract_invalid'):
            contract.validate_contract(2, routes)
        with self.assertRaisesRegex(ValueError, 'service_contract_invalid'):
            contract.validate_contract(1, {})

    def test_publication_guard_rejects_private_contract_data_and_route_literals(self):
        self.assertTrue(publication_errors([('application/_private_service_contract.py', b'fixture')]))
        self.assertTrue(publication_errors([('personal.sqlite', b'fixture')]))
        route = b'/' + b'api/' + b'v99/' + b'fixture'
        self.assertTrue(publication_errors([('tests/leak.py', route)]))
        self.assertEqual(publication_errors([('application/local.py', b"local_route = '/api/statistics/dashboard'")]), [])

    def test_missing_contract_never_opens_presence_transport(self):
        from application import tracker_presence
        with patch.object(tracker_presence.local_test, 'public_transport_blocked', return_value=False), \
             patch.object(tracker_presence, 'installation_id', return_value='fixture'), \
             patch.object(contract, '_load_contract', side_effect=ValueError('service_contract_unavailable')), \
             patch.object(tracker_presence, 'build_opener') as opener:
            tracker_presence._send_safely(False)
            opener.assert_not_called()

    def test_scoped_observations_require_their_own_explicit_operation(self):
        with contract_patch():
            version, original = contract._load_contract()
        with patch.object(contract, '_load_contract', return_value=(version, original)):
            with self.assertRaisesRegex(ValueError, 'service_operation_unavailable'):
                contract.resolve('remote:observations_scoped')
        with patch.object(contract, '_load_contract', return_value=(version, dict(original, **{
                'remote:observations_scoped': '/fixture/scoped_observations'}))):
            self.assertEqual(contract.resolve('remote:observations_scoped'), '/fixture/scoped_observations')

    def test_store_rejects_contract_without_scoped_observation_operation(self):
        with contract_patch():
            version, original = contract._load_contract()
        self.assertEqual(contract.validate_contract(version, original), original)
        with self.assertRaisesRegex(ValueError, 'store_service_contract_outdated'):
            contract.validate_store_contract(version, original)
        upgraded = dict(original, **{'remote:observations_scoped': '/fixture/scoped_observations'})
        self.assertEqual(contract.validate_store_contract(version, upgraded), upgraded)


if __name__ == '__main__':
    unittest.main()
