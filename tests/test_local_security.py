"""Regression checks for the local browser-origin boundary; no network or user data."""
import unittest
from unittest.mock import patch

from application import local_security


class LocalOriginSecurityTests(unittest.TestCase):
    def setUp(self):
        enabled = patch.object(local_security.local_test, 'enabled', return_value=False)
        self.addCleanup(enabled.stop)
        enabled.start()

    def test_allowed_origin_must_match_host_and_port(self):
        self.assertTrue(local_security.is_allowed_request(
            'elden-tracker.localhost:5000', 'http://elden-tracker.localhost:5000',
            'http://elden-tracker.localhost:5000/settings', 'same-origin'))
        for origin in ('null', 'https://elden-tracker.localhost:5000',
                       'http://elden-tracker.localhost', 'http://localhost:5000',
                       'http://elden-tracker.localhost:5000.attacker.example',
                       'http://elden-tracker.localhost:5000@attacker.example'):
            with self.subTest(origin=origin):
                self.assertFalse(local_security.is_allowed_request(
                    'elden-tracker.localhost:5000', origin=origin))

    def test_rejects_dns_rebinding_and_cross_site_fetch(self):
        for host in ('attacker.example:5000', '127.0.0.1.attacker.example:5000',
                     'localhost:8000', 'elden-tracker.localhost:8000'):
            with self.subTest(host=host):
                self.assertFalse(local_security.is_allowed_request(host))
        for fetch_site in ('cross-site', 'same-site'):
            with self.subTest(fetch_site=fetch_site):
                self.assertFalse(local_security.is_allowed_request(
                    'localhost:5000', fetch_site=fetch_site))

    def test_referer_cannot_disagree_even_with_matching_origin(self):
        self.assertFalse(local_security.is_allowed_request(
            'localhost:5000', origin='http://localhost:5000',
            referer='https://attacker.example/'))


if __name__ == '__main__':
    unittest.main()
