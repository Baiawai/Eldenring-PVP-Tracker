"""Reject a mismatch between Store flight mode and its native helpers."""
import argparse
from pathlib import Path

STEAM_MARKER = 'TRACKER_PING_FLIGHT_STEAM_V1'.encode('utf-16le')
NATIVE_MARKER = b'TRACKER_PING_FLIGHT_NATIVE_V1'


def check(steam_bytes, native_bytes, flight):
    steam_has = STEAM_MARKER in steam_bytes
    native_has = NATIVE_MARKER in native_bytes
    if steam_has != bool(flight) or native_has != bool(flight):
        raise ValueError('Steam/native ping helper build modes do not match the Store package mode')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('steam', type=Path)
    parser.add_argument('native', type=Path)
    parser.add_argument('--ping-diagnostic-flight', action='store_true')
    args = parser.parse_args()
    try:
        check(args.steam.read_bytes(), args.native.read_bytes(), args.ping_diagnostic_flight)
    except (OSError, ValueError) as exc:
        parser.exit(1, str(exc) + '\n')
    print('Steam and native ping helper build modes verified.')


if __name__ == '__main__':
    main()
