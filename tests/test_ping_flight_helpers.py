import unittest

from store.check_ping_flight_helpers import NATIVE_MARKER, STEAM_MARKER, check


class PingFlightHelperBuildTests(unittest.TestCase):
    def test_requires_both_instrumented_helpers_for_private_flight(self):
        check(b'normal steam', b'normal native', False)
        check(b'steam' + STEAM_MARKER, b'native' + NATIVE_MARKER, True)
        for steam, native, flight in (
            (b'steam', b'native', True),
            (b'steam' + STEAM_MARKER, b'native', True),
            (b'steam', b'native' + NATIVE_MARKER, True),
            (b'steam' + STEAM_MARKER, b'native' + NATIVE_MARKER, False),
        ):
            with self.assertRaises(ValueError):
                check(steam, native, flight)


if __name__ == '__main__':
    unittest.main()
